from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from loggrep.config import TimeSpec
from loggrep.time_spec import TimeWindow, resolve_time_window


@dataclass(frozen=True)
class TerminalJob:
    """Один терминал со своим окном времени."""

    terminal: str
    time: TimeSpec
    label: str | None = None

    @property
    def display_name(self) -> str:
        return self.label or self.terminal


def resolve_terminal_job(job: TerminalJob, *, now: datetime | None = None) -> TimeWindow:
    return resolve_time_window(job.time, now=now)


def union_time_window(jobs: tuple[TerminalJob, ...], *, now: datetime | None = None) -> TimeWindow:
    """Объединение окон всех терминалов — для discover (один проход по файлам)."""
    if not jobs:
        raise ValueError("union_time_window: пустой список терминалов")
    windows = [resolve_terminal_job(j, now=now) for j in jobs]
    return TimeWindow(
        start=min(w.start for w in windows),
        end=max(w.end for w in windows),
    )
