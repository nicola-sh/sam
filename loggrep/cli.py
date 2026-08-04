from __future__ import annotations

import argparse
import sys
from pathlib import Path

from loggrep.config import load_config, overlay_cli
from loggrep.discover import discover_files
from loggrep.infrastructure import (
    find_microservice,
    hosts_for_microservice,
    list_microservices,
    load_infrastructure,
)
from loggrep.remote_run import run_remote_job
from loggrep.run import run_batch_job, run_job
from loggrep.terminals import TerminalJob, union_time_window
from loggrep.time_spec import resolve_time_window


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="loggrep",
        description=(
            "Логи: локальный grep или скачивание с серверов по микросервису + день + фильтры + SCP"
        ),
    )
    p.add_argument(
        "-c",
        "--config",
        type=Path,
        default=Path("loggrep/config.yaml"),
        help="Путь к YAML-конфигу (по умолчанию loggrep/config.yaml)",
    )
    p.add_argument(
        "--infra",
        type=Path,
        help="Infrastructure YAML (servers/clusters/microservices), поверх config",
    )

    # --- remote: микросервис + день ---
    p.add_argument(
        "-s",
        "--service",
        metavar="NAME",
        help="Микросервис (id или name) — remote-режим",
    )
    p.add_argument(
        "-d",
        "--date",
        metavar="YYYY-MM-DD",
        help="День логов для remote-режима",
    )
    p.add_argument(
        "--hosts",
        metavar="IDS",
        help="Узлы через запятую (по умолчанию все в кластере)",
    )
    p.add_argument(
        "--full",
        action="store_true",
        help="Полный лог за день (без remote grep)",
    )
    p.add_argument(
        "--grep",
        metavar="TEXT",
        help="Remote grep (подстрока); иначе trace из config",
    )
    p.add_argument(
        "--download-dir",
        type=Path,
        help="Куда сохранять скачанные логи",
    )
    p.add_argument(
        "--list-services",
        action="store_true",
        help="Список микросервисов из infrastructure",
    )
    p.add_argument(
        "--list-hosts",
        metavar="SERVICE",
        help="Узлы для микросервиса",
    )

    # --- local filters ---
    p.add_argument("--last", metavar="DUR", help="Относительное окно: 30m, 1h, 2d")
    p.add_argument("--from", dest="time_from", metavar="TS", help="Начало окна")
    p.add_argument("--to", dest="time_to", metavar="TS", help="Конец окна")
    p.add_argument("--terminal", help="Фильтр по терминалу (начало строки / поле)")
    p.add_argument("--trace", help="Фильтр по trace id (подстрока)")
    p.add_argument("-o", "--output", type=Path, help="Файл результата (local mode)")
    p.add_argument(
        "--discover-only",
        action="store_true",
        help="Только список файлов-кандидатов (local mode)",
    )
    p.add_argument(
        "--no-scp",
        action="store_true",
        help="Не отправлять результат по SCP даже если включено в конфиге",
    )
    p.add_argument("-q", "--quiet", action="store_true", help="Меньше сообщений в stderr")
    return p


def _load_infra(cfg_path: Path, cfg) -> dict:
    if not cfg.infrastructure_file:
        raise ValueError(
            "Не задан infrastructure / infrastructure_file в конфиге (или --infra)"
        )
    return load_infrastructure(Path(cfg.infrastructure_file))


def _host_filter(args) -> tuple[str, ...]:
    raw = getattr(args, "hosts", None)
    if not raw:
        return ()
    return tuple(x.strip() for x in raw.split(",") if x.strip())


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)
    cfg = overlay_cli(cfg, args)

    # --- infrastructure introspection ---
    if args.list_services or args.list_hosts:
        try:
            infra = _load_infra(args.config, cfg)
        except ValueError as exc:
            print(f"Ошибка: {exc}", file=sys.stderr)
            return 2
        if args.list_services:
            for svc in list_microservices(infra):
                tt = svc.target_type
                tid = svc.target_id
                print(f"{svc.id}\t{svc.display_name}\t{tt}/{tid}\t{svc.service_dir}")
            return 0
        assert args.list_hosts
        svc = find_microservice(infra, args.list_hosts)
        for target in hosts_for_microservice(
            infra, svc, ssh_timeout_sec=cfg.remote.ssh_timeout_sec
        ):
            print(f"{target.host_id}\t{target.endpoint.host}\t{target.label}")
        return 0

    # --- remote mode ---
    if args.service:
        if not args.date:
            print("Ошибка: remote-режим требует --date YYYY-MM-DD", file=sys.stderr)
            return 2
        if cfg.is_batch:
            print("Ошибка: terminals[] несовместим с --service", file=sys.stderr)
            return 2
        try:
            infra = _load_infra(args.config, cfg)
        except ValueError as exc:
            print(f"Ошибка: {exc}", file=sys.stderr)
            return 2
        result = run_remote_job(
            cfg,
            infra,
            args.service,
            args.date,
            host_filter=_host_filter(args),
            full=args.full,
            grep=args.grep,
            do_scp=not args.no_scp,
            quiet=args.quiet,
        )
        return 0 if result.ok else 1

    # --- local mode ---
    if not cfg.sources:
        print(
            "Ошибка: локальный режим требует sources[] в конфиге; "
            "для remote используйте --service и --date",
            file=sys.stderr,
        )
        return 2

    if cfg.is_batch:
        if getattr(args, "terminal", None):
            print(
                "Ошибка: --terminal не совместим с terminals[] / terminals_file в конфиге",
                file=sys.stderr,
            )
            return 2
        jobs = tuple(
            TerminalJob(terminal=j.terminal, time=j.time, label=j.label)
            for j in cfg.terminals
        )
        window = union_time_window(jobs)
        skip_prune = any(j.time.disable for j in jobs)
    else:
        if cfg.time.disable and not cfg.filters.terminal and not cfg.filters.trace_ids:
            print(
                "Ошибка: time.disable=true без filters.terminal/trace_id — "
                "получится выгрузка всех строк. Задайте фильтр или окно времени.",
                file=sys.stderr,
            )
            return 2
        window = resolve_time_window(cfg.time)
        skip_prune = cfg.time.disable

    files = discover_files(
        cfg.sources,
        window,
        cfg.discovery,
        skip_date_prune=skip_prune,
    )
    if args.discover_only:
        for f in files:
            print(f.path)
        if not args.quiet:
            label = "union" if cfg.is_batch else "window"
            print(
                f"# candidates: {len(files)}  {label}={window.start} .. {window.end}",
                flush=True,
            )
        return 0

    if cfg.is_batch:
        result = run_batch_job(cfg, files, do_scp=not args.no_scp, quiet=args.quiet)
    else:
        result = run_job(cfg, window, files, do_scp=not args.no_scp, quiet=args.quiet)
    return 0 if result.ok else 1
