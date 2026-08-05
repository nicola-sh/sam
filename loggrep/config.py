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
    mode: str = "single"  # single | per_terminal | both
    dir: str = "~/logs/loggrep_terminals"
    terminal_path_template: str = "{terminal}.txt"


@dataclass(frozen=True)
class TerminalJobSpec:
    terminal: str
    time: TimeSpec
    label: str | None = None


@dataclass(frozen=True)
class ScpSpec:
    enabled: bool = False
    host: str = ""
    remote_dir: str = ""
    extra_args: tuple[str, ...] = ()


@dataclass(frozen=True)
class RemoteSpec:
    download_dir: str = "~/logs/loggrep_downloads"
    command_timeout_sec: float = 3600.0
    ssh_timeout_sec: float = 30.0
    parallel_hosts: int = 4


@dataclass(frozen=True)
class AppConfig:
    sources: tuple[SourceSpec, ...]
    time: TimeSpec
    filters: FilterSpec = field(default_factory=FilterSpec)
    discovery: DiscoverySpec = field(default_factory=DiscoverySpec)
    output: OutputSpec = field(default_factory=OutputSpec)
    scp: ScpSpec = field(default_factory=ScpSpec)
    remote: RemoteSpec = field(default_factory=RemoteSpec)
    line_timestamp_patterns: tuple[str, ...] = ()
    terminals: tuple[TerminalJobSpec, ...] = ()
    terminals_file: str | None = None
    infrastructure_file: str | None = None

    @property
    def is_batch(self) -> bool:
        return bool(self.terminals)

    @property
    def is_remote_capable(self) -> bool:
        return bool(self.infrastructure_file)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _expand(path: str) -> str:
    return os.path.expanduser(os.path.expandvars(path))


def _parse_time_block(raw: dict[str, Any], *, context: str) -> TimeSpec:
    return TimeSpec(
        last=_str_or_none(raw.get("last")),
        time_from=_str_or_none(raw.get("from") or raw.get("time_from")),
        time_to=_str_or_none(raw.get("to") or raw.get("time_to")),
        timezone=_str_or_none(raw.get("timezone")),
        disable=bool(raw.get("disable", False)),
    )


def _parse_terminal_jobs(
    items: list[Any],
    *,
    default_time: TimeSpec,
    context: str,
) -> tuple[TerminalJobSpec, ...]:
    jobs: list[TerminalJobSpec] = []
    seen: set[str] = set()
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"{context}[{idx}]: ожидается mapping")
        terminal = _str_or_none(item.get("terminal") or item.get("id"))
        if not terminal:
            raise ValueError(f"{context}[{idx}]: нужен terminal или id")
        if terminal in seen:
            raise ValueError(f"{context}[{idx}]: дубликат terminal {terminal!r}")
        seen.add(terminal)

        has_own_time = any(
            item.get(k) is not None
            for k in ("last", "from", "time_from", "to", "time_to", "disable")
        )
        time_spec = (
            _parse_time_block(item, context=f"{context}[{idx}]")
            if has_own_time
            else default_time
        )
        if not (
            time_spec.time_from
            or time_spec.time_to
            or time_spec.last
            or time_spec.disable
        ):
            raise ValueError(
                f"{context}[{idx}] terminal={terminal!r}: задайте from/to, last "
                "или глобальный time в конфиге"
            )

        label = _str_or_none(item.get("label"))
        jobs.append(TerminalJobSpec(terminal=terminal, time=time_spec, label=label))
    return tuple(jobs)


def _load_terminals_file(path: Path, *, default_time: TimeSpec) -> tuple[TerminalJobSpec, ...]:
    if not path.is_file():
        raise FileNotFoundError(f"terminals_file не найден: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        items = _as_list(raw.get("terminals"))
    else:
        raise ValueError(f"terminals_file: ожидается list или mapping: {path}")
    return _parse_terminal_jobs(items, default_time=default_time, context=str(path))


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
    if not sources and not raw.get("infrastructure") and not raw.get("infrastructure_file"):
        raise ValueError(
            "Нужен sources[].glob (локальный режим) или infrastructure / infrastructure_file (remote)"
        )

    t = raw.get("time") or {}
    if not isinstance(t, dict):
        raise ValueError("time: должен быть mapping")
    time_spec = _parse_time_block(t, context="time")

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
        mode=str(o.get("mode") or "single").strip().lower(),
        dir=_expand(str(o.get("dir") or "~/logs/loggrep_terminals")),
        terminal_path_template=str(o.get("terminal_path_template") or "{terminal}.txt"),
    )
    if output.mode not in ("single", "per_terminal", "both"):
        raise ValueError("output.mode: ожидается single|per_terminal|both")

    s = raw.get("scp") or {}
    if not isinstance(s, dict):
        raise ValueError("scp: должен быть mapping")
    scp = ScpSpec(
        enabled=bool(s.get("enabled", False)),
        host=str(s.get("host") or "").strip(),
        remote_dir=str(s.get("remote_dir") or "").rstrip("/"),
        extra_args=tuple(str(x) for x in _as_list(s.get("extra_args"))),
    )

    r = raw.get("remote") or {}
    if not isinstance(r, dict):
        raise ValueError("remote: должен быть mapping")
    remote = RemoteSpec(
        download_dir=_expand(str(r.get("download_dir") or "~/logs/loggrep_downloads")),
        command_timeout_sec=float(r.get("command_timeout_sec", 3600)),
        ssh_timeout_sec=float(r.get("ssh_timeout_sec", 30)),
        parallel_hosts=int(r.get("parallel_hosts", 4)),
    )

    infra_spec = _str_or_none(raw.get("infrastructure") or raw.get("infrastructure_file"))
    infrastructure_file = None
    if infra_spec:
        ip = Path(_expand(infra_spec))
        if not ip.is_absolute():
            ip = (path.parent / ip).resolve()
        infrastructure_file = str(ip)

    patterns = tuple(
        str(x)
        for x in _as_list(raw.get("line_timestamp_patterns"))
        if str(x).strip()
    )

    terminals_file = _str_or_none(raw.get("terminals_file"))
    terminals_file_path = None
    if terminals_file:
        tf = Path(_expand(terminals_file))
        if not tf.is_absolute():
            tf = (path.parent / tf).resolve()
        terminals_file_path = str(tf)

    inline_terminals = _parse_terminal_jobs(
        [x for x in _as_list(raw.get("terminals")) if x is not None],
        default_time=time_spec,
        context="terminals",
    ) if raw.get("terminals") else ()

    file_terminals: tuple[TerminalJobSpec, ...] = ()
    if terminals_file_path:
        file_terminals = _load_terminals_file(
            Path(terminals_file_path),
            default_time=time_spec,
        )

    terminals = inline_terminals + file_terminals
    if len(terminals) > 50:
        raise ValueError(
            f"Слишком много терминалов ({len(terminals)}); максимум 50 за один запуск"
        )
    seen_all: set[str] = set()
    for job in terminals:
        if job.terminal in seen_all:
            raise ValueError(f"Дубликат terminal {job.terminal!r}")
        seen_all.add(job.terminal)

    if terminals and filters.terminal:
        raise ValueError(
            "Задайте либо filters.terminal (один терминал), либо terminals[] / terminals_file"
        )

    if terminals and str(o.get("mode") or "").strip() == "":
        output = replace(output, mode="per_terminal")

    return AppConfig(
        sources=tuple(sources),
        time=time_spec,
        filters=filters,
        discovery=discovery,
        output=output,
        scp=scp,
        remote=remote,
        line_timestamp_patterns=patterns,
        terminals=terminals,
        terminals_file=terminals_file_path,
        infrastructure_file=infrastructure_file,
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

    remote = cfg.remote
    if getattr(args, "download_dir", None):
        remote = replace(remote, download_dir=str(Path(args.download_dir).expanduser()))

    infra = cfg.infrastructure_file
    if getattr(args, "infra", None):
        infra = str(Path(args.infra).expanduser())

    return replace(
        cfg,
        time=time,
        filters=filters,
        output=output,
        remote=remote,
        infrastructure_file=infra,
    )


def _str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
