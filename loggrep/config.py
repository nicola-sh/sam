from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class SourceSpec:
    glob: str
    recursive: bool = True


@dataclass(frozen=True)
class TimeSpec:
    """Окно времени: либо last, либо from/to; disable=true — только text-фильтры."""

    last: str | None = None
    time_from: str | None = None
    time_to: str | None = None
    timezone: str | None = None  # reserved; currently local time
    disable: bool = False


@dataclass(frozen=True)
class FilterSpec:
    terminal: str | None = None
    terminal_mode: str = "prefix"  # prefix | field
    terminal_field_separators: str = " \t;,|"
    trace_id: str | None = None
    trace_ids: tuple[str, ...] = ()
    # keep_no_ts: поведение для строк без sticky timestamp при включённом time-фильтре
    keep_untimed_with_text_match: bool = True


@dataclass(frozen=True)
class DiscoverySpec:
    filename_date_patterns: tuple[str, ...] = ()
    include_undated: bool = True
    follow_symlinks: bool = False


@dataclass(frozen=True)
class OutputSpec:
    path: str = "~/logs/loggrep_out.txt"
    encoding: str = "utf-8"
    header: bool = True
    annotate_source: bool = True


@dataclass(frozen=True)
class ScpSpec:
    enabled: bool = False
    host: str = ""
    remote_dir: str = ""
    extra_args: tuple[str, ...] = ()


@dataclass(frozen=True)
class AppConfig:
    sources: tuple[SourceSpec, ...]
    time: TimeSpec
    filters: FilterSpec = field(default_factory=FilterSpec)
    discovery: DiscoverySpec = field(default_factory=DiscoverySpec)
    output: OutputSpec = field(default_factory=OutputSpec)
    scp: ScpSpec = field(default_factory=ScpSpec)
    line_timestamp_patterns: tuple[str, ...] = ()


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _expand(path: str) -> str:
    return os.path.expanduser(os.path.expandvars(path))


def load_config(path: Path) -> AppConfig:
    if not path.is_file():
        raise FileNotFoundError(f"Конфиг не найден: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"Конфиг должен быть mapping YAML: {path}")

    sources_raw = _as_list(raw.get("sources"))
    sources: list[SourceSpec] = []
    for item in sources_raw:
        if isinstance(item, str):
            sources.append(SourceSpec(glob=_expand(item)))
        elif isinstance(item, dict) and item.get("glob"):
            sources.append(
                SourceSpec(
                    glob=_expand(str(item["glob"])),
                    recursive=bool(item.get("recursive", True)),
                )
            )
        else:
            raise ValueError(f"Некорректный sources[]: {item!r}")
    if not sources:
        raise ValueError("В конфиге нужен хотя бы один sources[].glob")

    t = raw.get("time") or {}
    if not isinstance(t, dict):
        raise ValueError("time: должен быть mapping")
    time_spec = TimeSpec(
        last=_str_or_none(t.get("last")),
        time_from=_str_or_none(t.get("from") or t.get("time_from")),
        time_to=_str_or_none(t.get("to") or t.get("time_to")),
        timezone=_str_or_none(t.get("timezone")),
        disable=bool(t.get("disable", False)),
    )

    f = raw.get("filters") or {}
    if not isinstance(f, dict):
        raise ValueError("filters: должен быть mapping")
    traces = tuple(
        str(x).strip()
        for x in _as_list(f.get("trace_ids") or [])
        if str(x).strip()
    )
    single = _str_or_none(f.get("trace_id"))
    if single and single not in traces:
        traces = (single, *traces)
    filters = FilterSpec(
        terminal=_str_or_none(f.get("terminal")),
        terminal_mode=str(f.get("terminal_mode") or "prefix").strip().lower(),
        terminal_field_separators=str(f.get("terminal_field_separators") or " \t;,|"),
        trace_id=single,
        trace_ids=traces,
        keep_untimed_with_text_match=bool(f.get("keep_untimed_with_text_match", True)),
    )
    if filters.terminal_mode not in ("prefix", "field"):
        raise ValueError("filters.terminal_mode: ожидается prefix|field")

    d = raw.get("discovery") or {}
    if not isinstance(d, dict):
        raise ValueError("discovery: должен быть mapping")
    discovery = DiscoverySpec(
        filename_date_patterns=tuple(
            str(x) for x in _as_list(d.get("filename_date_patterns")) if str(x).strip()
        ),
        include_undated=bool(d.get("include_undated", True)),
        follow_symlinks=bool(d.get("follow_symlinks", False)),
    )

    o = raw.get("output") or {}
    if not isinstance(o, dict):
        raise ValueError("output: должен быть mapping")
    output = OutputSpec(
        path=_expand(str(o.get("path") or "~/logs/loggrep_out.txt")),
        encoding=str(o.get("encoding") or "utf-8"),
        header=bool(o.get("header", True)),
        annotate_source=bool(o.get("annotate_source", True)),
    )

    s = raw.get("scp") or {}
    if not isinstance(s, dict):
        raise ValueError("scp: должен быть mapping")
    scp = ScpSpec(
        enabled=bool(s.get("enabled", False)),
        host=str(s.get("host") or "").strip(),
        remote_dir=str(s.get("remote_dir") or "").rstrip("/"),
        extra_args=tuple(str(x) for x in _as_list(s.get("extra_args"))),
    )

    patterns = tuple(
        str(x)
        for x in _as_list(raw.get("line_timestamp_patterns"))
        if str(x).strip()
    )

    return AppConfig(
        sources=tuple(sources),
        time=time_spec,
        filters=filters,
        discovery=discovery,
        output=output,
        scp=scp,
        line_timestamp_patterns=patterns,
    )


def overlay_cli(cfg: AppConfig, args: Any) -> AppConfig:
    time = cfg.time
    if getattr(args, "last", None):
        time = replace(time, last=args.last, time_from=None, time_to=None)
    if getattr(args, "time_from", None) or getattr(args, "time_to", None):
        time = replace(
            time,
            last=None if (args.time_from or args.time_to) else time.last,
            time_from=args.time_from or time.time_from,
            time_to=args.time_to or time.time_to,
        )

    filters = cfg.filters
    if getattr(args, "terminal", None):
        filters = replace(filters, terminal=args.terminal)
    if getattr(args, "trace", None):
        filters = replace(
            filters,
            trace_id=args.trace,
            trace_ids=(args.trace, *[t for t in filters.trace_ids if t != args.trace]),
        )

    output = cfg.output
    if getattr(args, "output", None):
        output = replace(output, path=str(Path(args.output).expanduser()))

    return replace(cfg, time=time, filters=filters, output=output)


def _str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
