from __future__ import annotations

import argparse
import sys
from pathlib import Path

from loggrep.config import load_config, overlay_cli
from loggrep.discover import discover_files
from loggrep.run import run_job
from loggrep.time_spec import resolve_time_window


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="loggrep",
        description="Отбор строк логов по времени, терминалу и/или trace id + SCP",
    )
    p.add_argument(
        "-c",
        "--config",
        type=Path,
        default=Path("loggrep/config.yaml"),
        help="Путь к YAML-конфигу (по умолчанию loggrep/config.yaml)",
    )
    p.add_argument("--last", metavar="DUR", help="Относительное окно: 30m, 1h, 2d")
    p.add_argument("--from", dest="time_from", metavar="TS", help="Начало окна")
    p.add_argument("--to", dest="time_to", metavar="TS", help="Конец окна")
    p.add_argument("--terminal", help="Фильтр по терминалу (начало строки / поле)")
    p.add_argument("--trace", help="Фильтр по trace id (подстрока)")
    p.add_argument("-o", "--output", type=Path, help="Файл результата")
    p.add_argument(
        "--discover-only",
        action="store_true",
        help="Только список файлов-кандидатов, без фильтрации",
    )
    p.add_argument(
        "--no-scp",
        action="store_true",
        help="Не отправлять результат по SCP даже если включено в конфиге",
    )
    p.add_argument("-q", "--quiet", action="store_true", help="Меньше сообщений в stderr")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)
    cfg = overlay_cli(cfg, args)
    if cfg.time.disable and not cfg.filters.terminal and not cfg.filters.trace_ids:
        print(
            "Ошибка: time.disable=true без filters.terminal/trace_id — "
            "получится выгрузка всех строк. Задайте фильтр или окно времени.",
            file=__import__("sys").stderr,
        )
        return 2
    window = resolve_time_window(cfg.time)
    files = discover_files(
        cfg.sources,
        window,
        cfg.discovery,
        skip_date_prune=cfg.time.disable,
    )
    if args.discover_only:
        for f in files:
            print(f.path)
        if not args.quiet:
            print(f"# candidates: {len(files)}  window={window.start} .. {window.end}", flush=True)
        return 0
    result = run_job(cfg, window, files, do_scp=not args.no_scp, quiet=args.quiet)
    return 0 if result.ok else 1
